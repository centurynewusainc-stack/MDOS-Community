import { createFileRoute, useRouter } from "@tanstack/react-router";
import { parseKnowledgeTarget } from "@/lib/document-navigation";
import { useEffect, useState, useCallback, useRef } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { notificationAPI, type AppNotification } from "@/lib/api/client";
import {
  UserPlus,
  CheckSquare,
  MessageSquare,
  AtSign,
  Sparkles,
  Bell,
  CheckCheck,
  Inbox,
  ArrowRight,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Markdown } from "@/components/ui/Markdown";

export const Route = createFileRoute("/notifications/")({
  component: NotificationsPage,
  head: () => ({
    meta: [
      { title: "通知中心 · MDOS 企业 AI 决策操作系统" },
      {
        name: "description",
        content: "集中查看任务分配、评论提及与成员邀请等所有通知。",
      },
    ],
  }),
});

const typeMeta: Record<string, { icon: LucideIcon; label: string; color: string }> = {
  task_assigned: { icon: CheckSquare, label: "任务分配", color: "text-chart-1 bg-chart-1/10" },
  mention: { icon: AtSign, label: "评论提及", color: "text-gold bg-gold/10" },
  comment: { icon: MessageSquare, label: "评论", color: "text-chart-2 bg-chart-2/10" },
  member_invited: { icon: UserPlus, label: "成员邀请", color: "text-chart-4 bg-chart-4/10" },
  insight: { icon: Sparkles, label: "智能洞察", color: "text-gold bg-gold/10" },
  action_reminder: { icon: Bell, label: "行动提醒", color: "text-danger bg-danger/10" },
};

const typeLabel = (t: string) => typeMeta[t]?.label ?? t;

function timeAgo(iso?: string | null): string {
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

function NotificationsPage() {
  const router = useRouter();
  const { org } = useAuth();
  const [items, setItems] = useState<AppNotification[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(0);
  const [filter, setFilter] = useState<"all" | "unread">("all");
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const load = useCallback(
    async (page = 0, append = false, f: "all" | "unread" = filterRef.current) => {
      if (!org) return;
      if (append) setLoadingMore(true);
      else setLoading(true);
      try {
        const data = await notificationAPI.list(org.id, page * 30, 30, f === "unread");
        setHasMore(data.has_more);
        setTotal(data.total);
        setItems((prev) => (append ? [...prev, ...data.items] : data.items));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [org],
  );

  const filterRef = useRef(filter);
  filterRef.current = filter;

  useEffect(() => {
    load(0, false, filter);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter]);

  const loadMore = () => {
    load(Math.ceil(items.length / 30), true, filter);
  };

  const unread = items.filter((n) => !n.is_read).length;
  const shown = filter === "unread" ? items.filter((n) => !n.is_read) : items;

  const toggleAll = () => {
    if (selected.size === shown.length) setSelected(new Set());
    else setSelected(new Set(shown.map((n) => n.id)));
  };

  const toggleOne = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const markRead = async (id?: string) => {
    if (!org) return;
    if (id) {
      await notificationAPI.markRead(org.id, id).catch(() => {});
      setItems((prev) => prev.map((x) => (x.id === id ? { ...x, is_read: true } : x)));
    } else {
      await notificationAPI.markAllRead(org.id).catch(() => {});
      setItems((prev) => prev.map((x) => ({ ...x, is_read: true })));
    }
    setSelected(new Set());
  };

  const remove = async (id?: string) => {
    if (!org) return;
    if (id) {
      await notificationAPI.delete(org.id, id).catch(() => {});
      setItems((prev) => prev.filter((x) => x.id !== id));
    } else {
      await notificationAPI.deleteAll(org.id).catch(() => {});
      setItems([]);
      setHasMore(false);
    }
    setSelected(new Set());
  };

  const navigateTo = (link?: string | null) => {
    if (!link) return;
    const knowledgeSearch = parseKnowledgeTarget(link);
    if (knowledgeSearch) router.navigate({ to: "/knowledge", search: knowledgeSearch });
    else if (/^\/daily(?:[?#]|$)/.test(link)) router.navigate({ to: "/daily" });
    else if (/^\/projects(?:[/?#]|$)/.test(link)) router.navigate({ to: "/projects" });
    else if (/^\/agents(?:[/?#]|$)/.test(link)) router.navigate({ to: "/agents" });
  };

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto px-8 py-8">
          <div className="mb-6">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              Notifications
            </div>
            <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">通知中心</h1>
            <p className="mt-2 text-[14px] text-muted-foreground">
              共 {total} 条通知，{unread} 条未读
              {items.length > 0 && (
                <span className="ml-2 text-[12px]">· 已加载 {items.length} 条</span>
              )}
            </p>
          </div>

          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-1.5 rounded-lg border border-border bg-surface p-0.5 text-[12px]">
              {(["all", "unread"] as const).map((f) => (
                <button
                  key={f}
                  onClick={() => {
                    setFilter(f);
                    setSelected(new Set());
                  }}
                  className={cn(
                    "rounded-md px-3 py-1 font-medium transition",
                    filter === f
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {f === "all" ? "全部" : `未读 (${unread})`}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setSelecting((s) => !s)}
                className="rounded-md border border-border bg-surface px-2.5 py-1 text-[11.5px] text-muted-foreground hover:text-foreground"
              >
                批量选择
              </button>
              {selecting && (
                <>
                  <button
                    onClick={toggleAll}
                    className="rounded-md border border-border bg-surface px-2.5 py-1 text-[11.5px] text-muted-foreground hover:text-foreground"
                  >
                    {selected.size === shown.length ? "取消全选" : "全选"}
                  </button>
                  <button
                    onClick={() => markRead()}
                    disabled={selected.size === 0}
                    className="rounded-md bg-primary px-2.5 py-1 text-[11.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  >
                    标记已读
                  </button>
                  <button
                    onClick={() => remove()}
                    disabled={selected.size === 0}
                    className="rounded-md border border-danger/30 bg-danger/10 px-2.5 py-1 text-[11.5px] font-medium text-danger hover:bg-danger/20 disabled:opacity-50"
                  >
                    删除
                  </button>
                </>
              )}
              <button
                onClick={() => markRead()}
                className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1 text-[11.5px] text-muted-foreground hover:text-foreground"
              >
                <CheckCheck className="h-3.5 w-3.5" /> 全部已读
              </button>
              <button
                onClick={() => remove()}
                disabled={items.length === 0}
                className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1 text-[11.5px] text-muted-foreground hover:text-danger disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" /> 清空
              </button>
            </div>
          </div>

          {loading ? (
            <div className="text-[13px] text-muted-foreground">加载中...</div>
          ) : shown.length === 0 ? (
            <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border py-20 text-muted-foreground">
              <Inbox className="h-10 w-10" />
              <span className="text-[13px]">暂无通知</span>
            </div>
          ) : (
            <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
              {shown.map((n) => {
                const meta = typeMeta[n.type] ?? typeMeta.comment;
                const Icon = meta.icon;
                const isSelected = selected.has(n.id);
                return (
                  <div
                    key={n.id}
                    className={cn(
                      "flex items-center gap-4 border-b border-border px-5 py-4 transition last:border-b-0",
                      !n.is_read && "bg-gold/[0.04]",
                      isSelected && "bg-primary/[0.04]",
                    )}
                  >
                    {selecting && (
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onChange={() => toggleOne(n.id)}
                        className="h-4 w-4 accent-[var(--color-gold)]"
                      />
                    )}
                    <span
                      className={cn(
                        "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg",
                        meta.color,
                      )}
                    >
                      <Icon className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13.5px] font-medium text-foreground">
                          {n.title}
                        </span>
                        {!n.is_read && (
                          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-gold" />
                        )}
                      </div>
                      {n.body && <Markdown content={n.body} compact className="mt-0.5" />}
                      <div className="mt-1.5 flex items-center gap-3 text-[11px] text-muted-foreground/80">
                        {n.actor_name && <span>{n.actor_name}</span>}
                        <span className="rounded-full bg-muted px-2 py-0.5">
                          {typeLabel(n.type)}
                        </span>
                        <span>{timeAgo(n.created_at)}</span>
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      {n.link && (
                        <button
                          onClick={() => navigateTo(n.link)}
                          className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground"
                        >
                          查看 <ArrowRight className="h-3 w-3" />
                        </button>
                      )}
                      {!n.is_read && (
                        <button
                          onClick={() => markRead(n.id)}
                          className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground"
                        >
                          <CheckCheck className="h-3 w-3" /> 已读
                        </button>
                      )}
                      <button
                        onClick={() => remove(n.id)}
                        className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted-foreground hover:border-danger/30 hover:text-danger"
                        title="删除"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
          {hasMore && (
            <div className="mt-4 flex justify-center">
              <button
                onClick={loadMore}
                disabled={loadingMore}
                className="rounded-lg border border-border bg-surface px-5 py-2 text-[12.5px] font-medium text-muted-foreground hover:text-foreground disabled:opacity-50"
              >
                {loadingMore ? "加载中..." : `加载更多（${items.length}/${total}）`}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
