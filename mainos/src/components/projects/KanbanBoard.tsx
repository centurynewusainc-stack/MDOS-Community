import { useMemo, useState, useEffect } from "react";
import { cn } from "@/lib/utils";
import { projectAPI, type Project, type ProjectTask, type TaskComment } from "@/lib/api/client";
import { Avatar, AvatarStack } from "./Avatar";
import { TaskCard } from "./TaskCard";
import { Markdown } from "@/components/ui/Markdown";
import {
  Plus,
  Filter,
  LayoutGrid,
  List,
  GanttChartSquare,
  Search,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Sparkles,
  TrendingUp,
  AlertTriangle,
  CircleDot,
  X,
  Trash2,
  MessageSquare,
  Send,
  CheckCircle2,
} from "lucide-react";
import { toast } from "sonner";
import { applyDragPlan, planTaskDrop, rollbackDragPlan } from "./kanban-state";

const healthMap = {
  on_track: { label: "健康", color: "bg-success" },
  at_risk: { label: "关注", color: "bg-gold" },
  off_track: { label: "偏离", color: "bg-danger" },
};

const statuses = [
  { key: "backlog", label: "待规划", color: "bg-muted-foreground/40" },
  { key: "todo", label: "待启动", color: "bg-chart-5/70" },
  { key: "doing", label: "进行中", color: "bg-chart-1/80" },
  { key: "review", label: "评审中", color: "bg-gold/80" },
  { key: "done", label: "已完成", color: "bg-success/80" },
];

const priorities = ["P0", "P1", "P2", "P3"];

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "";
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  return new Date(iso).toLocaleDateString();
}

export interface OrgMember {
  user_id: string;
  full_name: string;
}

export function KanbanBoard({
  orgId,
  project,
  tasks,
  members,
  onTasksChanged,
  onProjectChanged,
}: {
  orgId: string;
  project: Project | null;
  tasks: ProjectTask[];
  members: OrgMember[];
  onTasksChanged: () => void;
  onProjectChanged: () => void;
}) {
  const [assignee, setAssignee] = useState<string | "all">("all");
  const [query, setQuery] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [editing, setEditing] = useState<ProjectTask | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const [overStatus, setOverStatus] = useState<string | null>(null);
  const [dropIndex, setDropIndex] = useState<{ status: string; index: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [boardTasks, setBoardTasks] = useState(tasks);
  const [view, setView] = useState<"kanban" | "list" | "timeline">("kanban");
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const [multiSelect, setMultiSelect] = useState<Set<string>>(new Set());
  const [collapsedLanes, setCollapsedLanes] = useState<Record<string, boolean>>(() => {
    try {
      const raw = localStorage.getItem("mdos:collapsedLanes");
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem("mdos:collapsedLanes", JSON.stringify(collapsedLanes));
    } catch {
      // storage unavailable, ignore
    }
  }, [collapsedLanes]);

  useEffect(() => {
    setBoardTasks(tasks);
  }, [tasks]);

  const memberOptions = useMemo(
    () => members.filter((m) => m.full_name).map((m) => ({ value: m.user_id, label: m.full_name })),
    [members],
  );

  const filtered = useMemo(() => {
    return boardTasks.filter((t) => {
      if (assignee !== "all" && t.assignee_user_id !== assignee) return false;
      if (query && !t.title.toLowerCase().includes(query.toLowerCase())) return false;
      return true;
    });
  }, [assignee, query, boardTasks]);

  const byStatus = useMemo(() => {
    const map: Record<string, ProjectTask[]> = {
      backlog: [],
      todo: [],
      doing: [],
      review: [],
      done: [],
    };
    filtered.forEach((t) => map[t.status].push(t));
    return map;
  }, [filtered]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (busy || showCreate || editing) return;
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (!focusKey) return;

      const flat = filtered.map((t) => t.id);
      const idx = flat.indexOf(focusKey);
      if (idx < 0) return;

      const move = (delta: number) => {
        const next = flat[(idx + delta + flat.length) % flat.length];
        if (e.shiftKey) {
          setMultiSelect((prev) => {
            const s = new Set(prev);
            if (s.has(next)) s.delete(next);
            else s.add(next);
            return s;
          });
        }
        setFocusKey(next);
        document.getElementById(`task-${next}`)?.scrollIntoView({ block: "nearest" });
      };

      if (e.key === "ArrowUp") {
        e.preventDefault();
        move(-1);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        move(1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        const task = boardTasks.find((t) => t.id === focusKey);
        if (task) setEditing(task);
      } else if (e.key === "Escape") {
        if (multiSelect.size > 0) {
          e.preventDefault();
          setMultiSelect(new Set());
        }
      } else if (e.key === "Tab") {
        // allow tab to move focus naturally
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, showCreate, editing, focusKey, filtered, boardTasks, multiSelect]);

  if (!project) {
    return (
      <div className="flex flex-1 items-center justify-center text-muted-foreground">
        请选择一个项目
      </div>
    );
  }

  const done = boardTasks.filter((t) => t.status === "done").length;
  const doing = boardTasks.filter((t) => t.status === "doing" || t.status === "review").length;
  const blockedP0 = boardTasks.filter((t) => t.priority === "P0" && t.status !== "done").length;
  const memberNames = Object.values(project.member_names ?? {});
  const ownerNames = project.owner_name ? [project.owner_name] : [];

  async function reload() {
    onTasksChanged();
    onProjectChanged();
  }

  async function createTask(data: {
    title: string;
    description?: string;
    status?: string;
    priority?: string;
    assignee_user_id?: string;
    due_label?: string;
    tags?: string[];
  }) {
    setBusy(true);
    try {
      await projectAPI.createTask(orgId, project!.id, data);
      toast.success("任务已创建");
      setShowCreate(false);
      await reload();
    } catch (e: any) {
      toast.error(e?.message || "创建失败");
    } finally {
      setBusy(false);
    }
  }

  async function updateTask(taskId: string, data: Parameters<typeof projectAPI.updateTask>[3]) {
    setBusy(true);
    try {
      const updated = await projectAPI.updateTask(orgId, project!.id, taskId, data);
      toast.success("任务已更新");
      setEditing(updated);
      await reload();
    } catch (e: any) {
      toast.error(e?.message || "更新失败");
    } finally {
      setBusy(false);
    }
  }

  async function deleteTask(taskId: string) {
    if (!confirm("确定删除该任务吗？")) return;
    setBusy(true);
    try {
      await projectAPI.deleteTask(orgId, project!.id, taskId);
      toast.success("任务已删除");
      setEditing(null);
      await reload();
    } catch (e: any) {
      toast.error(e?.message || "删除失败");
    } finally {
      setBusy(false);
    }
  }

  async function batchMove(status: string) {
    if (multiSelect.size === 0 || busy) return;
    setBusy(true);
    const ids = [...multiSelect];
    try {
      for (const id of ids) {
        await projectAPI.updateTask(orgId, project!.id, id, { status });
      }
      toast.success(`已移动 ${ids.length} 个任务`);
      setMultiSelect(new Set());
      await reload();
    } catch (e: any) {
      toast.error(e?.message || "批量移动失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleDrop(status: string) {
    const taskId = dragging;
    const targetIndex =
      dropIndex?.status === status
        ? dropIndex.index
        : boardTasks.filter((task) => task.status === status).length;
    setOverStatus(null);
    setDropIndex(null);
    setDragging(null);
    if (!taskId || busy) return;
    let plan;
    try {
      plan = planTaskDrop(boardTasks, taskId, status, targetIndex);
    } catch {
      return;
    }
    setBoardTasks((current) => applyDragPlan(current, plan));
    setBusy(true);
    let phase = plan.statusChanged ? "状态更新" : "排序";
    try {
      if (plan.statusChanged) {
        await projectAPI.updateTask(orgId, project!.id, taskId, { status });
      }
      phase = "排序";
      await projectAPI.reorderTasks(orgId, project!.id, plan.targetLaneIds);
      toast.success(plan.statusChanged ? "任务已移动" : "排序已保存");
      await reload();
    } catch (error) {
      setBoardTasks((current) => rollbackDragPlan(current, plan));
      toast.error(`${phase}失败：${error instanceof Error ? error.message : "请稍后重试"}`);
      await reload().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-background">
      <div className="border-b border-border bg-surface/50 px-6 pt-5 pb-4">
        <div className="flex items-start justify-between gap-6">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
              <span className="font-mono">{project.code}</span>
              <span>·</span>
              <span>{project.quarter}</span>
              <span className="ml-2 inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5">
                <span className={cn("h-1.5 w-1.5 rounded-full", healthMap[project.health].color)} />
                {healthMap[project.health].label}
              </span>
            </div>
            <div className="mt-1.5 flex items-center gap-3">
              <h1 className="text-[22px] font-semibold tracking-tight">{project.name}</h1>
              <button className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground">
                当前项目 <ChevronDown className="h-3 w-3" />
              </button>
            </div>
            <div className="mt-2 flex items-center gap-5 text-[12px] text-muted-foreground">
              <span>
                预算 <span className="tabular-nums text-foreground">{project.budget}</span>
              </span>
              <span>
                成员 <AvatarStack names={memberNames} max={5} size="xs" />
              </span>
              {ownerNames.length > 0 && (
                <span>
                  负责人 <Avatar name={ownerNames[0]} size="xs" />
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-col items-end gap-2">
            <div className="hidden items-center gap-3 text-[10.5px] text-muted-foreground/70 lg:flex">
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded border border-border bg-surface px-1 font-mono text-[10px]">
                  ↑
                </kbd>
                <kbd className="rounded border border-border bg-surface px-1 font-mono text-[10px]">
                  ↓
                </kbd>
                选择任务
              </span>
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded border border-border bg-surface px-1 font-mono text-[10px]">
                  Enter
                </kbd>
                查看详情
              </span>
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded border border-border bg-surface px-1 font-mono text-[10px]">
                  Shift
                </kbd>
                <kbd className="rounded border border-border bg-surface px-1 font-mono text-[10px]">
                  ↑↓
                </kbd>
                批量选择
              </span>
            </div>
            <div className="flex items-center gap-1.5 rounded-lg border border-border bg-surface p-0.5 text-[12px]">
              {(
                [
                  { key: "kanban", icon: LayoutGrid, label: "看板" },
                  { key: "list", icon: List, label: "列表" },
                  { key: "timeline", icon: GanttChartSquare, label: "时间线" },
                ] as const
              ).map(({ key, icon: Icon, label }) => (
                <button
                  key={key}
                  onClick={() => setView(key)}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition",
                    view === key
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <Icon className="h-3.5 w-3.5" /> {label}
                </button>
              ))}
            </div>
            <button
              onClick={() => setShowCreate(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-[12.5px] font-medium text-primary-foreground hover:opacity-90"
            >
              <Plus className="h-3.5 w-3.5" /> 新建任务
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-4 gap-3">
          <StatCard
            label="项目进度"
            value={`${project.progress}%`}
            icon={TrendingUp}
            tone="primary"
            bar={project.progress}
          />
          <StatCard
            label="进行中任务"
            value={String(doing)}
            icon={CircleDot}
            tone="chart"
            sub={`${boardTasks.length} 项总量`}
          />
          <StatCard
            label="已完成"
            value={String(done)}
            icon={Sparkles}
            tone="success"
            sub={`看板实时`}
          />
          <StatCard
            label="P0 待处理"
            value={String(blockedP0)}
            icon={AlertTriangle}
            tone="danger"
            sub="需 CEO 关注"
          />
        </div>
      </div>

      <div className="flex items-center gap-3 border-b border-border bg-surface/30 px-6 py-2.5">
        <div className="relative w-[260px]">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索任务标题…"
            className="h-8 w-full rounded-md border border-border bg-surface pl-8 pr-3 text-[12px] outline-none focus:border-ring"
          />
        </div>
        <button className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11.5px] text-muted-foreground hover:text-foreground">
          <Filter className="h-3 w-3" /> 筛选
        </button>
        <select
          value={assignee}
          onChange={(e) => setAssignee(e.target.value)}
          className="h-8 rounded-md border border-border bg-surface px-2 py-1 text-[11.5px] text-muted-foreground outline-none focus:border-ring"
        >
          <option value="all">全部负责人</option>
          {memberOptions.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
      </div>

      {multiSelect.size > 0 && (
        <div className="flex items-center justify-between gap-3 border-b border-gold/25 bg-gold/[0.05] px-6 py-2">
          <div className="flex items-center gap-2 text-[12px] text-foreground/80">
            <CheckCircle2 className="h-3.5 w-3.5 text-gold" />
            已选择 {multiSelect.size} 个任务
            <span className="hidden text-[10.5px] text-muted-foreground md:inline">
              · Shift+↑↓ 增减选择 · Esc 取消
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground">移动到</span>
            {statuses.map((s) => (
              <button
                key={s.key}
                onClick={() => batchMove(s.key)}
                disabled={busy}
                className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2.5 py-1 text-[11.5px] text-muted-foreground hover:border-gold/40 hover:text-foreground disabled:opacity-50"
              >
                <span className={cn("h-1.5 w-1.5 rounded-full", s.color)} />
                {s.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {view === "kanban" && (
        <div className="flex-1 min-h-0 overflow-x-auto overflow-y-hidden">
          <div className="flex h-full gap-3 px-6 py-4 min-w-max">
            {statuses.map((s) => {
              const list = byStatus[s.key];
              const isOver = overStatus === s.key;
              const isCollapsed = collapsedLanes[s.key];
              return (
                <section
                  key={s.key}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setOverStatus(s.key);
                  }}
                  onDragLeave={() => {
                    setOverStatus((cur) => (cur === s.key ? null : cur));
                    setDropIndex((cur) => (cur?.status === s.key ? null : cur));
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    handleDrop(s.key);
                  }}
                  className={cn(
                    "flex h-full flex-col rounded-xl border bg-surface-2/40 transition",
                    isCollapsed ? "w-[52px]" : "w-[288px]",
                    isOver ? "border-primary/60 ring-1 ring-primary/30" : "border-border",
                  )}
                >
                  <header className="flex items-center justify-between px-3 py-2.5 border-b border-border">
                    {isCollapsed ? (
                      <button
                        onClick={() => setCollapsedLanes((c) => ({ ...c, [s.key]: false }))}
                        title={`展开「${s.label}」`}
                        className="mx-auto flex flex-col items-center gap-1.5 text-muted-foreground hover:text-foreground"
                      >
                        <ChevronRight className="h-3.5 w-3.5" />
                        <span className="text-[9px] font-semibold [writing-mode:vertical-rl] tracking-wide">
                          {s.label} · {list.length}
                        </span>
                      </button>
                    ) : (
                      <>
                        <div className="flex items-center gap-2">
                          <span className={cn("h-2 w-2 rounded-full", s.color)} />
                          <span className="text-[12.5px] font-semibold">{s.label}</span>
                          <span className="text-[11px] text-muted-foreground tabular-nums">
                            {list.length}
                          </span>
                        </div>
                        <div className="flex items-center">
                          <button
                            onClick={() => setCollapsedLanes((c) => ({ ...c, [s.key]: true }))}
                            title={`折叠「${s.label}」`}
                            className="rounded p-1 text-muted-foreground hover:bg-surface-2 hover:text-foreground"
                          >
                            <ChevronLeft className="h-3.5 w-3.5" />
                          </button>
                          <button
                            onClick={() => setShowCreate(true)}
                            title={`在「${s.label}」新建任务`}
                            className="rounded p-1 text-muted-foreground hover:bg-surface-2 hover:text-foreground"
                          >
                            <Plus className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </>
                    )}
                  </header>
                  {!isCollapsed && (
                    <div className="flex-1 min-h-0 overflow-y-auto p-2 space-y-2">
                      {list.map((t, i) => (
                        <div
                          key={t.id}
                          id={`task-${t.id}`}
                          tabIndex={0}
                          onClick={() => setFocusKey(t.id)}
                          onFocus={() => setFocusKey(t.id)}
                          onDragOver={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setOverStatus(s.key);
                            const rect = e.currentTarget.getBoundingClientRect();
                            const before = e.clientY < rect.top + rect.height / 2;
                            setDropIndex({ status: s.key, index: before ? i : i + 1 });
                          }}
                          onDrop={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            handleDrop(s.key);
                          }}
                          className={cn(
                            "relative rounded-lg transition outline-none",
                            focusKey === t.id && "ring-2 ring-primary/50",
                            multiSelect.has(t.id) && "ring-2 ring-gold bg-gold/[0.06]",
                            dropIndex?.status === s.key &&
                              dropIndex.index === i &&
                              dragging !== t.id &&
                              "shadow-[0_-2px_0_0_var(--color-gold)]",
                            dropIndex?.status === s.key &&
                              dropIndex.index === i + 1 &&
                              dragging !== t.id &&
                              "shadow-[0_2px_0_0_var(--color-gold)]",
                          )}
                        >
                          <TaskCard
                            task={t}
                            onOpen={setEditing}
                            onDragStart={(task) => setDragging(task.id)}
                            onDragEnd={() => {
                              setDragging(null);
                              setDropIndex(null);
                            }}
                          />
                        </div>
                      ))}
                      {list.length === 0 && (
                        <div
                          onDragOver={(e) => {
                            e.preventDefault();
                            setOverStatus(s.key);
                            setDropIndex({ status: s.key, index: 0 });
                          }}
                          onDrop={(e) => {
                            e.preventDefault();
                            handleDrop(s.key);
                          }}
                          className="rounded-lg border border-dashed border-border py-8 text-center text-[11.5px] text-muted-foreground"
                        >
                          暂无任务
                        </div>
                      )}
                    </div>
                  )}
                </section>
              );
            })}
          </div>
        </div>
      )}

      {view === "list" && (
        <ListView filtered={filtered} memberOptions={memberOptions} onOpen={setEditing} />
      )}

      {view === "timeline" && (
        <TimelineView
          filtered={filtered}
          onOpen={setEditing}
          onUpdate={(taskId, data) => {
            projectAPI
              .updateTask(orgId, project.id, taskId, data)
              .then(() => {
                toast.success("任务日期已更新");
                reload();
              })
              .catch((e: any) => toast.error(e?.message || "更新失败"));
          }}
        />
      )}

      {showCreate && (
        <TaskForm
          title="新建任务"
          memberOptions={memberOptions}
          busy={busy}
          onClose={() => setShowCreate(false)}
          onSubmit={createTask}
        />
      )}

      {editing && (
        <TaskDetailDrawer
          task={editing}
          orgId={orgId}
          memberOptions={memberOptions}
          busy={busy}
          onClose={() => setEditing(null)}
          onUpdate={updateTask}
          onDelete={deleteTask}
          onTasksChanged={onTasksChanged}
        />
      )}
    </div>
  );
}

function TimelineView({
  filtered,
  onOpen,
  onUpdate,
}: {
  filtered: ProjectTask[];
  onOpen: (task: ProjectTask) => void;
  onUpdate: (taskId: string, data: { start_date: string; due_date: string }) => void;
}) {
  const dayMs = 86400000;
  const today = new Date();
  today.setHours(0, 0, 0, 0);

  const dated = filtered.filter((t) => t.start_date && t.due_date);
  const undated = filtered.filter((t) => !t.start_date || !t.due_date);

  let min: Date, max: Date;
  if (dated.length === 0) {
    min = new Date(today);
    max = new Date(today);
    max.setDate(max.getDate() + 7);
  } else {
    min = new Date(
      Math.min(...dated.map((t) => new Date(t.start_date!).getTime()), today.getTime()),
    );
    max = new Date(Math.max(...dated.map((t) => new Date(t.due_date!).getTime())));
  }
  min.setHours(0, 0, 0, 0);
  max.setHours(0, 0, 0, 0);

  const totalDays = Math.max(1, Math.round((max.getTime() - min.getTime()) / dayMs) + 1);
  const dayWidth = 44;
  const todayX =
    today >= min && today <= max
      ? Math.round((today.getTime() - min.getTime()) / dayMs) * dayWidth
      : null;

  const days: Date[] = [];
  for (let i = 0; i < totalDays; i++) {
    const d = new Date(min);
    d.setDate(d.getDate() + i);
    days.push(d);
  }

  const toIso = (d: Date) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  const left = (t: ProjectTask) => {
    const start = new Date(t.start_date!);
    if (start < min) return 0;
    return Math.round((start.getTime() - min.getTime()) / dayMs) * dayWidth;
  };
  const width = (t: ProjectTask) => {
    const start = new Date(t.start_date!);
    const end = new Date(t.due_date!);
    const s = start < min ? min : start;
    const e = end > max ? max : end;
    return Math.max(30, Math.round((e.getTime() - s.getTime()) / dayMs + 1) * dayWidth - 6);
  };

  const barColor: Record<string, string> = {
    backlog: "bg-muted-foreground/50",
    todo: "bg-chart-5/70",
    doing: "bg-chart-1",
    review: "bg-gold",
    done: "bg-success",
  };
  const priorityRing: Record<string, string> = {
    P0: "ring-danger",
    P1: "ring-gold",
    P2: "ring-chart-1/50",
    P3: "ring-transparent",
  };

  const header = days[0].toLocaleDateString("zh-CN", { month: "short" });
  const headerLabel =
    days[0].getMonth() === days[days.length - 1].getMonth()
      ? `${header} ${days[0].getDate()}-${days[days.length - 1].getDate()}`
      : `${header} - ${days[days.length - 1].toLocaleDateString("zh-CN", { month: "short", day: "numeric" })}`;

  const [drag, setDrag] = useState<{
    id: string;
    mode: "move" | "start" | "end";
    start: Date;
    due: Date;
    deltaDays: number;
  } | null>(null);

  const startDrag = (e: React.PointerEvent, t: ProjectTask, mode: "move" | "start" | "end") => {
    e.stopPropagation();
    e.preventDefault();
    const start = new Date(t.start_date!);
    const due = new Date(t.due_date!);
    const startX = e.clientX;
    setDrag({ id: t.id, mode, start, due, deltaDays: 0 });

    const onMove = (ev: PointerEvent) => {
      const deltaDays = Math.round((ev.clientX - startX) / dayWidth);
      setDrag((d) => (d ? { ...d, deltaDays } : d));
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setDrag((d) => {
        if (!d) return null;
        const newStart = new Date(d.start);
        const newDue = new Date(d.due);
        if (d.mode === "move") {
          newStart.setDate(newStart.getDate() + d.deltaDays);
          newDue.setDate(newDue.getDate() + d.deltaDays);
        } else if (d.mode === "start") {
          newStart.setDate(newStart.getDate() + d.deltaDays);
          if (newStart.getTime() >= newDue.getTime()) newStart.setDate(newDue.getDate() - 1);
        } else {
          newDue.setDate(newDue.getDate() + d.deltaDays);
          if (newDue.getTime() <= newStart.getTime()) newDue.setDate(newStart.getDate() + 1);
        }
        if (d.deltaDays !== 0) {
          onUpdate(d.id, { start_date: toIso(newStart), due_date: toIso(newDue) });
        }
        return null;
      });
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const dragPreview = drag
    ? (() => {
        const ns = new Date(drag.start);
        const nd = new Date(drag.due);
        if (drag.mode === "move") {
          ns.setDate(ns.getDate() + drag.deltaDays);
          nd.setDate(nd.getDate() + drag.deltaDays);
        } else if (drag.mode === "start") {
          ns.setDate(ns.getDate() + drag.deltaDays);
          if (ns.getTime() >= nd.getTime()) ns.setDate(nd.getDate() - 1);
        } else {
          nd.setDate(nd.getDate() + drag.deltaDays);
          if (nd.getTime() <= ns.getTime()) nd.setDate(ns.getDate() + 1);
        }
        return { id: drag.id, start: ns, due: nd };
      })()
    : null;

  const previewLeft = (id: string) => {
    if (dragPreview?.id !== id) return null;
    const start = dragPreview.start < min ? min : dragPreview.start;
    return Math.round((start.getTime() - min.getTime()) / dayMs) * dayWidth;
  };
  const previewWidth = (id: string) => {
    if (dragPreview?.id !== id) return null;
    const s = dragPreview.start < min ? min : dragPreview.start;
    const e = dragPreview.due > max ? max : dragPreview.due;
    return Math.max(30, Math.round((e.getTime() - s.getTime()) / dayMs + 1) * dayWidth - 6);
  };

  return (
    <div className="flex-1 min-h-0 overflow-auto px-6 py-4">
      <div className="min-w-max">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-3 text-[11.5px] text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-chart-1" /> 进行中
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-gold" /> 评审中
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-success" /> 已完成
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-muted-foreground/50" /> 待启动
            </span>
          </div>
          <div className="flex items-center gap-4">
            {dragPreview && (
              <div className="text-[11px] font-medium text-gold">
                拖动中：{dragPreview.start.toLocaleDateString("zh-CN")} →{" "}
                {dragPreview.due.toLocaleDateString("zh-CN")}
              </div>
            )}
            <div className="hidden xl:block text-[11px] text-muted-foreground/70">
              拖动条形整体移动 · 拖动两端调整起止
            </div>
            <div className="text-[11.5px] text-muted-foreground">
              今日 <span className="font-mono">{today.toLocaleDateString("zh-CN")}</span>
            </div>
          </div>
        </div>

        <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
          <div className="flex border-b border-border bg-surface-2/40">
            <div className="flex w-60 shrink-0 items-center justify-between border-r border-border px-4 py-2.5">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                任务 · {headerLabel}
              </span>
              <span className="text-[11px] text-muted-foreground">
                {dated.length}/{filtered.length}
              </span>
            </div>
            <div className="relative flex">
              <div
                className="flex text-center text-[10px] font-medium text-muted-foreground"
                style={{ width: totalDays * dayWidth }}
              >
                {days.map((d, i) => {
                  const isFirst = d.getDate() === 1 || i === 0;
                  const weekend = d.getDay() === 0 || d.getDay() === 6;
                  return (
                    <div
                      key={d.toISOString()}
                      className={cn(
                        "shrink-0 py-2.5",
                        weekend && "bg-muted/30",
                        isFirst && "text-foreground",
                      )}
                      style={{ width: dayWidth }}
                    >
                      {d.getDate()}
                    </div>
                  );
                })}
              </div>
              {todayX !== null && (
                <div
                  className="absolute top-0 bottom-0 w-px bg-danger/60"
                  style={{ left: todayX }}
                />
              )}
            </div>
          </div>

          <div className="divide-y divide-border">
            {dated.length === 0 && (
              <div className="px-4 py-8 text-center text-[12.5px] text-muted-foreground">
                暂无已设置起止日期的任务
              </div>
            )}
            {dated.map((t) => {
              const isDragging = drag?.id === t.id;
              const pl = isDragging ? previewLeft(t.id) : left(t);
              const pw = isDragging ? previewWidth(t.id) : width(t);
              const barLeft = pl ?? left(t);
              const barWidth = pw ?? width(t);
              return (
                <div
                  key={t.id}
                  className="group flex items-stretch hover:bg-surface-2/30 transition"
                >
                  <div
                    className="flex w-60 shrink-0 items-center gap-2 border-r border-border px-4 py-3 cursor-pointer"
                    onClick={() => onOpen(t)}
                  >
                    <span
                      className={cn(
                        "inline-flex items-center rounded border px-1 py-0 text-[9.5px] font-semibold",
                        t.priority === "P0"
                          ? "bg-danger/10 text-danger border-danger/30"
                          : t.priority === "P1"
                            ? "bg-gold/15 text-gold border-gold/30"
                            : "bg-muted text-muted-foreground border-border",
                      )}
                    >
                      {t.priority}
                    </span>
                    <span className="truncate text-[12.5px] font-medium text-foreground">
                      {t.title}
                    </span>
                    {t.assignee_name && <Avatar name={t.assignee_name} size="xs" />}
                  </div>
                  <div className="relative" style={{ width: totalDays * dayWidth }}>
                    {days.map((d, i) => {
                      const weekend = d.getDay() === 0 || d.getDay() === 6;
                      return (
                        <div
                          key={d.toISOString()}
                          className={cn(
                            "absolute top-0 bottom-0 border-l border-border/40",
                            weekend && "bg-muted/30",
                          )}
                          style={{ left: i * dayWidth, width: dayWidth }}
                        />
                      );
                    })}
                    <div
                      onPointerDown={(e) => startDrag(e, t, "move")}
                      className={cn(
                        "absolute top-1/2 h-6 -translate-y-1/2 rounded-md bg-gradient-to-r text-[10.5px] font-medium text-white shadow-sm ring-1 ring-black/10 cursor-grab select-none transition hover:brightness-110 active:cursor-grabbing",
                        barColor[t.status] ?? "bg-muted-foreground/50",
                        priorityRing[t.priority],
                        isDragging && "opacity-80 ring-2 ring-white/40",
                      )}
                      style={{ left: barLeft, width: barWidth }}
                    >
                      {barWidth > 60 && <span className="truncate px-2">{t.progress}%</span>}
                      <span
                        onPointerDown={(e) => startDrag(e, t, "start")}
                        className="absolute left-0 top-0 h-full w-2 cursor-ew-resize rounded-l-md hover:bg-black/20"
                      />
                      <span
                        onPointerDown={(e) => startDrag(e, t, "end")}
                        className="absolute right-0 top-0 h-full w-2 cursor-ew-resize rounded-r-md hover:bg-black/20"
                      />
                    </div>
                  </div>
                </div>
              );
            })}

            {undated.map((t) => (
              <div
                key={t.id}
                className="flex items-center gap-2 px-4 py-2.5 text-[12px] text-muted-foreground"
              >
                <span className="text-[10px] uppercase tracking-wide">未排期</span>
                <span className="truncate">{t.title}</span>
                {t.assignee_name && <Avatar name={t.assignee_name} size="xs" />}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function ListView({
  filtered,
  memberOptions,
  onOpen,
}: {
  filtered: ProjectTask[];
  memberOptions: { value: string; label: string }[];
  onOpen: (task: ProjectTask) => void;
}) {
  const statusLabel = (key: string) => statuses.find((s) => s.key === key)?.label ?? key;
  const memberName = (id?: string | null) =>
    memberOptions.find((m) => m.value === id)?.label ?? "未分配";

  if (filtered.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center text-[13px] text-muted-foreground">
        暂无任务
      </div>
    );
  }

  return (
    <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4">
      <div className="rounded-xl border border-border bg-card shadow-card overflow-hidden">
        <table className="w-full text-left">
          <thead className="border-b border-border bg-surface-2/40">
            <tr>
              {["优先级", "任务", "状态", "负责人", "截止", "进度"].map((h) => (
                <th
                  key={h}
                  className="px-4 py-2.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {filtered.map((t) => {
              const s = statuses.find((x) => x.key === t.status);
              return (
                <tr
                  key={t.id}
                  onClick={() => onOpen(t)}
                  className="cursor-pointer transition hover:bg-surface-2/40"
                >
                  <td className="px-4 py-3">
                    <span
                      className={cn(
                        "inline-flex items-center rounded border px-1.5 py-0 text-[10px] font-semibold tabular-nums",
                        t.priority === "P0"
                          ? "bg-danger/10 text-danger border-danger/30"
                          : t.priority === "P1"
                            ? "bg-gold/15 text-gold border-gold/30"
                            : t.priority === "P2"
                              ? "bg-chart-1/10 text-chart-1 border-chart-1/30"
                              : "bg-muted text-muted-foreground border-border",
                      )}
                    >
                      {t.priority}
                    </span>
                  </td>
                  <td className="max-w-[320px] px-4 py-3">
                    <div className="truncate text-[13px] font-medium text-foreground">
                      {t.title}
                    </div>
                    {(t.tags ?? []).length > 0 && (
                      <div className="mt-0.5 flex items-center gap-1.5">
                        {t.tags!.slice(0, 3).map((tag) => (
                          <span key={tag} className="text-[10.5px] text-muted-foreground">
                            #{tag}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-flex items-center gap-1.5 text-[12px] text-foreground">
                      <span className={cn("h-1.5 w-1.5 rounded-full", s?.color)} />
                      {statusLabel(t.status)}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-flex items-center gap-1.5 text-[12px] text-muted-foreground">
                      {t.assignee_name ? <Avatar name={t.assignee_name} size="xs" /> : null}
                      {memberName(t.assignee_user_id)}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-[12px] text-muted-foreground">
                    {t.due_label ?? "—"}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-muted">
                        <div
                          className="h-full rounded-full bg-[image:var(--gradient-gold)]"
                          style={{ width: `${t.progress}%` }}
                        />
                      </div>
                      <span className="text-[11px] tabular-nums text-muted-foreground">
                        {t.progress}%
                      </span>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
  icon: Icon,
  tone,
  sub,
  bar,
}: {
  label: string;
  value: string;
  icon: any;
  tone: "primary" | "chart" | "success" | "danger";
  sub?: string;
  bar?: number;
}) {
  const toneClass = {
    primary: "text-primary bg-primary/10",
    chart: "text-chart-1 bg-chart-1/10",
    success: "text-success bg-success/10",
    danger: "text-danger bg-danger/10",
  }[tone];
  return (
    <div className="rounded-lg border border-border bg-surface p-3">
      <div className="flex items-center justify-between">
        <span className="text-[11px] text-muted-foreground">{label}</span>
        <span className={cn("flex h-6 w-6 items-center justify-center rounded-md", toneClass)}>
          <Icon className="h-3.5 w-3.5" />
        </span>
      </div>
      <div className="mt-1.5 flex items-baseline gap-2">
        <span className="text-[22px] font-semibold tracking-tight tabular-nums">{value}</span>
        {sub && <span className="text-[11px] text-muted-foreground">{sub}</span>}
      </div>
      {bar !== undefined && (
        <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted">
          <div
            className="h-full rounded-full bg-[image:var(--gradient-gold)]"
            style={{ width: `${bar}%` }}
          />
        </div>
      )}
    </div>
  );
}

function TaskForm({
  title,
  memberOptions,
  busy,
  onClose,
  onSubmit,
}: {
  title: string;
  memberOptions: { value: string; label: string }[];
  busy: boolean;
  onClose: () => void;
  onSubmit: (data: {
    title: string;
    description?: string;
    status: string;
    priority: string;
    assignee_user_id?: string;
    due_label?: string;
    tags?: string[];
  }) => void;
}) {
  const [t, setT] = useState("");
  const [desc, setDesc] = useState("");
  const [status, setStatus] = useState("todo");
  const [priority, setPriority] = useState("P2");
  const [assigneeId, setAssigneeId] = useState("");
  const [due, setDue] = useState("");
  const [tags, setTags] = useState("");

  const canSubmit = t.trim().length > 0 && !busy;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-xl">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-[16px] font-semibold text-foreground">{title}</h3>
          <button onClick={onClose} className="rounded-md p-1 hover:bg-muted">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-4">
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">任务标题</label>
            <input
              value={t}
              onChange={(e) => setT(e.target.value)}
              placeholder="输入任务标题..."
              className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
              autoFocus
            />
          </div>
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">描述</label>
            <textarea
              value={desc}
              onChange={(e) => setDesc(e.target.value)}
              placeholder="补充任务描述..."
              rows={3}
              className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-[13px] outline-none focus:border-primary resize-none"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-[13px] font-medium text-foreground">状态</label>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
              >
                {statuses.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-[13px] font-medium text-foreground">优先级</label>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
              >
                {priorities.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-[13px] font-medium text-foreground">负责人</label>
              <select
                value={assigneeId}
                onChange={(e) => setAssigneeId(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
              >
                <option value="">未分配</option>
                {memberOptions.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-[13px] font-medium text-foreground">截止</label>
              <input
                value={due}
                onChange={(e) => setDue(e.target.value)}
                placeholder="如 8月 12"
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
              />
            </div>
          </div>
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">标签</label>
            <input
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="逗号分隔，如：战略, 复盘"
              className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
            />
          </div>
          <div className="flex gap-2 pt-2">
            <button
              onClick={onClose}
              className="flex-1 rounded-lg border border-border px-3 py-2 text-[13px] font-medium hover:bg-muted"
            >
              取消
            </button>
            <button
              onClick={() =>
                onSubmit({
                  title: t.trim(),
                  description: desc.trim() || undefined,
                  status,
                  priority,
                  assignee_user_id: assigneeId || undefined,
                  due_label: due.trim() || undefined,
                  tags: tags
                    .split(/[,，]/)
                    .map((s) => s.trim())
                    .filter(Boolean),
                })
              }
              disabled={!canSubmit}
              className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              {busy ? "保存中..." : "创建"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function TaskDetailDrawer({
  task,
  orgId,
  memberOptions,
  busy,
  onClose,
  onUpdate,
  onDelete,
  onTasksChanged,
}: {
  task: ProjectTask;
  orgId: string;
  memberOptions: { value: string; label: string }[];
  busy: boolean;
  onClose: () => void;
  onUpdate: (taskId: string, data: Parameters<typeof projectAPI.updateTask>[3]) => void;
  onDelete: (taskId: string) => void;
  onTasksChanged: () => void;
}) {
  const [t, setT] = useState(task.title);
  const [desc, setDesc] = useState(task.description ?? "");
  const [status, setStatus] = useState<ProjectTask["status"]>(task.status);
  const [priority, setPriority] = useState<ProjectTask["priority"]>(task.priority);
  const [assigneeId, setAssigneeId] = useState(task.assignee_user_id ?? "");
  const [due, setDue] = useState(task.due_label ?? "");
  const [startDate, setStartDate] = useState(task.start_date ?? "");
  const [dueDate, setDueDate] = useState(task.due_date ?? "");
  const [tags, setTags] = useState((task.tags ?? []).join(", "));
  const [progress, setProgress] = useState(task.progress);
  const [dirty, setDirty] = useState(false);
  const [comments, setComments] = useState<TaskComment[]>([]);
  const [commentInput, setCommentInput] = useState("");
  const [commentsLoading, setCommentsLoading] = useState(true);
  const [commentBusy, setCommentBusy] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);

  const mentionCandidates = useMemo(() => {
    if (!mentionQuery) return memberOptions;
    return memberOptions.filter((m) => m.label.toLowerCase().includes(mentionQuery.toLowerCase()));
  }, [mentionQuery, memberOptions]);

  useEffect(() => {
    let cancelled = false;
    setCommentsLoading(true);
    projectAPI
      .taskComments(orgId, task.project_id, task.id)
      .then((list) => {
        if (!cancelled) setComments(list);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setCommentsLoading(false);
      });
    projectAPI
      .markTaskCommentsRead(orgId, task.project_id, task.id)
      .then(() => onTasksChanged())
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [onTasksChanged, orgId, task.project_id, task.id]);

  function addComment() {
    const content = commentInput.trim();
    if (!content || commentBusy) return;
    setCommentBusy(true);
    projectAPI
      .addTaskComment(orgId, task.project_id, task.id, content)
      .then((c) => {
        setComments((prev) => [...prev, c]);
        setCommentInput("");
        onTasksChanged();
      })
      .catch((e) => toast.error(e?.message || "评论发送失败"))
      .finally(() => setCommentBusy(false));
  }

  function markDirty() {
    setDirty(true);
  }

  function save() {
    onUpdate(task.id, {
      title: t.trim(),
      description: desc.trim() || undefined,
      status,
      priority,
      assignee_user_id: assigneeId || undefined,
      due_label: due.trim() || undefined,
      start_date: startDate || null,
      due_date: dueDate || null,
      tags: tags
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean),
      progress,
    });
    setDirty(false);
  }

  const reviewerNames = task.reviewer_names ?? [];

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex h-full w-[440px] max-w-full flex-col overflow-y-auto border-l border-border bg-card shadow-2xl"
      >
        <div className="flex items-start justify-between px-6 pt-6 pb-4 border-b border-border">
          <div className="min-w-0 flex-1 pr-4">
            <input
              value={t}
              onChange={(e) => {
                setT(e.target.value);
                markDirty();
              }}
              className="w-full bg-transparent text-[17px] font-semibold text-foreground outline-none focus:border-b focus:border-primary"
            />
            <div className="mt-2 flex items-center gap-2">
              <span className="font-mono text-[10.5px] text-muted-foreground">
                {task.id.slice(0, 8)}
              </span>
              <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                {reviewerNames.length > 0 && (
                  <>
                    评审 <AvatarStack names={reviewerNames} max={3} size="xs" />
                  </>
                )}
              </span>
            </div>
          </div>
          <div className="flex items-center gap-1">
            <button
              onClick={() => onDelete(task.id)}
              disabled={busy}
              className="rounded-md p-1.5 text-muted-foreground hover:bg-danger/10 hover:text-danger disabled:opacity-50"
              title="删除任务"
            >
              <Trash2 className="h-4 w-4" />
            </button>
            <button onClick={onClose} className="rounded-md p-1.5 hover:bg-muted">
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="space-y-5 px-6 py-5">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                状态
              </label>
              <select
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value as ProjectTask["status"]);
                  markDirty();
                }}
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              >
                {statuses.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                优先级
              </label>
              <select
                value={priority}
                onChange={(e) => {
                  setPriority(e.target.value as ProjectTask["priority"]);
                  markDirty();
                }}
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              >
                {priorities.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                负责人
              </label>
              <select
                value={assigneeId}
                onChange={(e) => {
                  setAssigneeId(e.target.value);
                  markDirty();
                }}
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              >
                <option value="">未分配</option>
                {memberOptions.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                截止
              </label>
              <input
                value={due}
                onChange={(e) => {
                  setDue(e.target.value);
                  markDirty();
                }}
                placeholder="如 8月 12"
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                开始日期
              </label>
              <input
                type="date"
                value={startDate}
                onChange={(e) => {
                  setStartDate(e.target.value);
                  markDirty();
                }}
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
                结束日期
              </label>
              <input
                type="date"
                value={dueDate}
                onChange={(e) => {
                  setDueDate(e.target.value);
                  markDirty();
                }}
                className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
              />
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
              进度
            </label>
            <div className="flex items-center gap-3">
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={progress}
                onChange={(e) => {
                  setProgress(Number(e.target.value));
                  markDirty();
                }}
                className="flex-1 accent-[var(--color-gold)]"
              />
              <span className="w-10 text-right text-[12.5px] font-semibold tabular-nums text-foreground">
                {progress}%
              </span>
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
              描述
            </label>
            <textarea
              value={desc}
              onChange={(e) => {
                setDesc(e.target.value);
                markDirty();
              }}
              rows={4}
              placeholder="补充任务描述..."
              className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px] outline-none focus:border-primary resize-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-muted-foreground">
              标签
            </label>
            <input
              value={tags}
              onChange={(e) => {
                setTags(e.target.value);
                markDirty();
              }}
              placeholder="逗号分隔，如：战略, 复盘"
              className="h-9 w-full rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
            />
          </div>

          <div>
            <label className="mb-1.5 flex items-center gap-1.5 text-[12px] font-medium text-muted-foreground">
              <MessageSquare className="h-3.5 w-3.5" />
              评论（{comments.length}）
            </label>
            <div className="space-y-2.5">
              {commentsLoading ? (
                <div className="py-2 text-[12px] text-muted-foreground">加载中...</div>
              ) : comments.length === 0 ? (
                <div className="py-2 text-[12px] text-muted-foreground">暂无评论，写下第一条吧</div>
              ) : (
                comments.map((c) => (
                  <div key={c.id} className="rounded-lg border border-border bg-surface-2/40 p-3">
                    <div className="flex items-center gap-2">
                      <Avatar name={c.author_name || "匿名"} size="xs" />
                      <span className="text-[12px] font-medium text-foreground">
                        {c.author_name || "匿名"}
                      </span>
                      <span className="text-[10.5px] text-muted-foreground">
                        {formatRelativeTime(c.created_at)}
                      </span>
                    </div>
                    <Markdown content={c.content} compact className="mt-1.5" />
                  </div>
                ))
              )}
            </div>
            <div className="relative mt-2.5 flex items-end gap-2">
              {mentionQuery !== null && (
                <div className="absolute bottom-full left-0 z-20 mb-1 max-h-40 w-56 overflow-y-auto rounded-lg border border-border bg-card p-1 shadow-elevated">
                  {mentionCandidates.length === 0 ? (
                    <div className="px-2 py-1.5 text-[11.5px] text-muted-foreground">
                      无匹配成员
                    </div>
                  ) : (
                    mentionCandidates.map((m) => (
                      <button
                        key={m.value}
                        onClick={() => {
                          setCommentInput((prev) => {
                            const idx = prev.lastIndexOf("@");
                            return idx >= 0 ? prev.slice(0, idx) + `@${m.label} ` : prev;
                          });
                          setMentionQuery(null);
                        }}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12px] text-foreground hover:bg-surface-2"
                      >
                        <Avatar name={m.label} size="xs" />
                        {m.label}
                      </button>
                    ))
                  )}
                </div>
              )}
              <textarea
                value={commentInput}
                onChange={(e) => {
                  const v = e.target.value;
                  setCommentInput(v);
                  const idx = v.lastIndexOf("@");
                  if (idx >= 0) {
                    const q = v.slice(idx + 1);
                    setMentionQuery(q);
                  } else {
                    setMentionQuery(null);
                  }
                }}
                rows={2}
                placeholder="添加评论... 使用 @ 提及成员"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) addComment();
                  if (e.key === "Escape") setMentionQuery(null);
                }}
                className="flex-1 resize-none rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px] outline-none focus:border-primary"
              />
              <button
                onClick={addComment}
                disabled={!commentInput.trim() || commentBusy}
                className="inline-flex h-9 items-center gap-1 rounded-lg bg-primary px-3 text-[12.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                发送
              </button>
            </div>
          </div>
        </div>

        <div className="mt-auto px-6 py-4 border-t border-border flex gap-2">
          <button
            onClick={save}
            disabled={!dirty || busy}
            className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
          >
            {busy ? "保存中..." : "保存修改"}
          </button>
        </div>
      </div>
    </div>
  );
}
