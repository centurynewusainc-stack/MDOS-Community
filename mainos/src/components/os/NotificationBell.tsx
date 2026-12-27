import { useState, useEffect, useRef, useCallback } from "react";
import { useRouter } from "@tanstack/react-router";
import { parseKnowledgeTarget } from "@/lib/document-navigation";
import {
  Bell,
  CheckCheck,
  ArrowRight,
  UserPlus,
  CheckSquare,
  MessageSquare,
  AtSign,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { notificationAPI, type AppNotification, API_BASE } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import { Markdown } from "@/components/ui/Markdown";

const typeIcon: Record<string, { icon: LucideIcon; color: string }> = {
  task_assigned: { icon: CheckSquare, color: "text-chart-1 bg-chart-1/10" },
  mention: { icon: AtSign, color: "text-gold bg-gold/10" },
  comment: { icon: MessageSquare, color: "text-chart-2 bg-chart-2/10" },
  member_invited: { icon: UserPlus, color: "text-chart-4 bg-chart-4/10" },
  insight: { icon: Sparkles, color: "text-gold bg-gold/10" },
};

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

export function NotificationBell({ orgId }: { orgId: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<AppNotification[]>([]);
  const [loaded, setLoaded] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    if (!orgId) return;
    try {
      const data = await notificationAPI.list(orgId);
      setItems(data.items);
      setUnread(data.unread);
      setLoaded(true);
    } catch {
      /* ignore */
    }
  }, [orgId]);

  useEffect(() => {
    load();
    const id = setInterval(load, 30000);
    return () => clearInterval(id);
  }, [load]);

  useEffect(() => {
    if (!orgId) return;
    let disposed = false;
    let es: EventSource | null = null;
    notificationAPI
      .streamTicket(orgId)
      .then(({ ticket }) => {
        if (disposed) return;
        es = new EventSource(
          `${API_BASE}/notifications/stream?org_id=${orgId}&ticket=${encodeURIComponent(ticket)}`,
        );
        es.addEventListener("notification", (e) => {
          if (disposed) return;
          try {
            const n = JSON.parse((e as MessageEvent).data) as AppNotification;
            setItems((prev) => [n, ...prev.filter((x) => x.id !== n.id)].slice(0, 50));
            setUnread((u) => u + 1);
          } catch {
            /* ignore malformed payload */
          }
        });
      })
      .catch(() => undefined);

    return () => {
      disposed = true;
      es?.close();
    };
  }, [orgId]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const handleItemClick = async (n: AppNotification) => {
    if (!n.is_read) {
      setUnread((u) => Math.max(0, u - 1));
      setItems((prev) => prev.map((x) => (x.id === n.id ? { ...x, is_read: true } : x)));
      notificationAPI.markRead(orgId, n.id).catch(() => {});
    }
    setOpen(false);
    const target = n.link || "/";
    const knowledgeSearch = parseKnowledgeTarget(target);
    if (/^\/daily(?:[?#]|$)/.test(target)) {
      router.navigate({ to: "/daily" });
    } else if (knowledgeSearch) {
      router.navigate({ to: "/knowledge", search: knowledgeSearch });
    } else if (target.startsWith("/projects")) {
      router.navigate({ to: "/projects" });
    } else if (target.startsWith("/agents")) {
      router.navigate({ to: "/agents" });
    } else {
      router.navigate({ to: "/" });
    }
  };

  const handleMarkAll = async () => {
    await notificationAPI.markAllRead(orgId).catch(() => {});
    setUnread(0);
    setItems((prev) => prev.map((x) => ({ ...x, is_read: true })));
  };

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        aria-label={unread > 0 ? `通知中心，${unread} 条未读` : "通知中心"}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-surface hover:bg-surface-2 transition"
      >
        <Bell className="h-4 w-4 text-muted-foreground" />
        {unread > 0 && (
          <span className="absolute -top-1 -right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[9px] font-bold text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 top-full mt-2 w-[360px] max-w-[90vw] overflow-hidden rounded-xl border border-border bg-card shadow-elevated z-50">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <div className="text-[13.5px] font-semibold text-foreground">通知</div>
            {unread > 0 && (
              <button
                onClick={handleMarkAll}
                className="inline-flex items-center gap-1 text-[11.5px] text-muted-foreground hover:text-foreground transition"
              >
                <CheckCheck className="h-3.5 w-3.5" /> 全部已读
              </button>
            )}
          </div>

          <div className="max-h-[420px] overflow-y-auto">
            {!loaded ? (
              <div className="px-4 py-8 text-center text-[12px] text-muted-foreground">
                加载中...
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center text-[12px] text-muted-foreground">
                暂无通知
              </div>
            ) : (
              items.slice(0, 20).map((n) => {
                const meta = typeIcon[n.type] ?? typeIcon.comment;
                const Icon = meta.icon;
                return (
                  <button
                    key={n.id}
                    onClick={() => handleItemClick(n)}
                    className={cn(
                      "w-full flex items-start gap-3 px-4 py-3 text-left transition hover:bg-surface-2/60",
                      !n.is_read && "bg-gold/[0.04]",
                    )}
                  >
                    <span
                      className={cn(
                        "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg",
                        meta.color,
                      )}
                    >
                      <Icon className="h-3.5 w-3.5" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-[12.5px] font-medium text-foreground truncate">
                          {n.title}
                        </span>
                        <span className="shrink-0 text-[10px] text-muted-foreground">
                          {timeAgo(n.created_at)}
                        </span>
                      </div>
                      {n.body && <Markdown content={n.body} compact className="mt-0.5" />}
                      <div className="mt-1 flex items-center justify-between">
                        <span className="text-[10px] text-muted-foreground/70">
                          {n.actor_name ? `${n.actor_name} · ` : ""}
                          {n.type}
                        </span>
                        {!n.is_read && <span className="h-1.5 w-1.5 rounded-full bg-gold" />}
                      </div>
                    </div>
                    <ArrowRight className="mt-1 h-3 w-3 shrink-0 text-muted-foreground/50" />
                  </button>
                );
              })
            )}
          </div>

          <button
            onClick={() => {
              setOpen(false);
              router.navigate({ to: "/notifications" });
            }}
            className="w-full flex items-center justify-center gap-1.5 border-t border-border px-4 py-2.5 text-[12px] font-medium text-gold hover:bg-surface-2/40 transition"
          >
            查看全部通知
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
